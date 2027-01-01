"""노드 키로 암호화하고 복호화하는지 확인합니다.

Windows 의 머신 키(NCrypt)는 가짜 DLL 로 ctypes 의 인자와 호출 순서만 확인합니다. 실제 동작은 노드에서 확인합니다.
"""

from __future__ import annotations

import ctypes
import struct
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from ujucluster.agent import keys
from ujucluster.crypto import encrypt_for, oaep
from ujucluster.errors import ClusterError
from ujucluster.settings import AgentSettings


def public_blob(key: rsa.RSAPublicKey) -> bytes:
    """`NCryptExportKey` 가 내보내는 `RSAPUBLICBLOB` 입니다."""
    numbers = key.public_numbers()
    exponent, modulus = numbers.e.to_bytes(3, "big"), numbers.n.to_bytes(key.key_size // 8, "big")
    return struct.pack("<6I", 0x31415352, key.key_size, len(exponent), len(modulus), 0, 0) + exponent + modulus


# =============================================================================
# PEM 파일의 키
# =============================================================================


def test_a_file_key_is_created_once_and_only_its_owner_reads_it(tmp_path: Path) -> None:
    path = tmp_path / "keys" / "node.pem"
    created = keys.FileKey(path)
    assert keys.FileKey(path).public_key_pem() == created.public_key_pem()
    assert created.decrypt(encrypt_for(created.public_key_pem(), b"secret")) == b"secret"
    if sys.platform != "win32":
        # Windows 의 파일 권한은 ACL 이 정하고 이 값에 나오지 않습니다.
        assert path.stat().st_mode & 0o077 == 0


def test_a_file_key_needs_a_path() -> None:
    with pytest.raises(ClusterError, match="requires \\[agent\\] key_file"):
        keys.open_node_key(AgentSettings(key_provider="file"))


def test_an_unknown_oaep_hash_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported OAEP hash: md5"):
        oaep("md5")


def test_a_blob_that_is_not_an_rsa_public_key_is_rejected() -> None:
    with pytest.raises(ValueError, match="too short"):
        keys.rsa_public_blob_to_pem(b"\0" * 8)
    with pytest.raises(ValueError, match="magic"):
        keys.rsa_public_blob_to_pem(b"\0" * 24)


# =============================================================================
# Windows 의 머신 키
# =============================================================================

NTE_BAD_KEYSET = 0x80090016
NTE_DEVICE_NOT_READY = 0x80090030


def signed(status: int) -> int:
    """ctypes 는 `SECURITY_STATUS` 를 부호 있는 정수로 반환합니다."""
    return ctypes.c_long(status - (1 << 32)).value


class FakeNCrypt:
    """NCrypt 함수의 일부를 `cryptography` 의 RSA 키로 구현한 가짜 DLL 입니다."""

    def __init__(self, *, provider_status: int = 0) -> None:
        self.provider_status = provider_status
        self.key: rsa.RSAPrivateKey | None = None
        self.calls: list[str] = []
        self.properties: dict[str, int] = {}

    def NCryptOpenStorageProvider(self, provider_ref, name, flags) -> int:
        self.calls.append(f"open provider {name.value}")
        return self.provider_status

    def NCryptOpenKey(self, provider, key_ref, name, spec, flags) -> int:
        self.calls.append(f"open key {name.value} {flags:#x}")
        return 0 if self.key else signed(NTE_BAD_KEYSET)

    def NCryptCreatePersistedKey(self, provider, key_ref, algorithm, name, spec, flags) -> int:
        self.calls.append(f"create {algorithm.value} {name.value} {flags:#x}")
        return 0

    def NCryptSetProperty(self, key, name, value_ref, size, flags) -> int:
        self.properties[name.value] = value_ref._obj.value
        return 0

    def NCryptFinalizeKey(self, key, flags) -> int:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=self.properties["Length"])
        return 0

    def NCryptExportKey(self, key, export_key, blob_type, parameters, output, output_size, size_ref, flags) -> int:
        assert blob_type.value == "RSAPUBLICBLOB"
        return self._answer(public_blob(self.key.public_key()), output, size_ref)

    def NCryptDecrypt(self, key, source, size, padding_ref, output, output_size, size_ref, flags) -> int:
        assert flags == 4  # NCRYPT_PAD_OAEP_FLAG
        padding = oaep(padding_ref._obj.pszAlgId.lower())
        return self._answer(self.key.decrypt(source.raw[:size], padding), output, size_ref)

    @staticmethod
    def _answer(data: bytes, output, size_ref) -> int:
        size_ref._obj.value = len(data)
        if output is not None:
            ctypes.memmove(output, data, len(data))
        return 0


@pytest.fixture
def ncrypt(monkeypatch: pytest.MonkeyPatch) -> FakeNCrypt:
    fake = FakeNCrypt()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: fake, raising=False)
    return fake


@pytest.mark.parametrize(
    ("storage", "oaep_hash", "provider", "properties"),
    [
        ("cng", "sha256", "Microsoft Software Key Storage Provider", {"Length": 2048, "Export Policy": 0}),
        ("tpm", "sha1", "Microsoft Platform Crypto Provider", {"Length": 2048}),
    ],
)
def test_a_machine_key_is_created_and_decrypts(
    ncrypt: FakeNCrypt, storage: str, oaep_hash: str, provider: str, properties: dict
) -> None:
    settings = AgentSettings(key_provider=storage, key_name="test-key", oaep_hash=oaep_hash)
    key = keys.open_node_key(settings)
    assert (key.storage, key.oaep_hash) == (storage, oaep_hash)
    assert ncrypt.calls == [f"open provider {provider}", "open key test-key 0x20", "create RSA test-key 0x20"]
    assert ncrypt.properties == properties
    assert key.decrypt(encrypt_for(key.public_key_pem(), b"secret", oaep_hash)) == b"secret"

    again = keys.open_node_key(settings)
    assert again.public_key_pem() == key.public_key_pem()
    assert ncrypt.calls[3:] == [f"open provider {provider}", "open key test-key 0x20"]


def test_a_node_without_a_tpm_is_told_to_use_cng(ncrypt: FakeNCrypt) -> None:
    ncrypt.provider_status = signed(NTE_DEVICE_NOT_READY)
    with pytest.raises(ClusterError, match=r"TPM .* 0x80090030[\s\S]*key_provider = \"cng\""):
        keys.open_node_key(AgentSettings(key_provider="tpm"))
    with pytest.raises(keys.NCryptError, match="NCryptOpenStorageProvider failed"):
        keys.open_node_key(AgentSettings(key_provider="cng"))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 에서는 실제 키를 만듭니다")
def test_a_machine_key_works_only_on_windows() -> None:
    with pytest.raises(ClusterError, match="works only on Windows"):
        keys.open_node_key(AgentSettings(key_provider="tpm"))
