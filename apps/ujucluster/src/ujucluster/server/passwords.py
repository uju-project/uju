"""자격 증명을 등록할 때 도메인 비밀번호가 맞는지 LDAP 으로 확인합니다. 로그인에는 쓰지 않습니다."""

from __future__ import annotations

from ..errors import UnauthorizedError


def verify_password(account: str, password: str, *, ldap_url: str, upn_suffix: str = "") -> None:
    """LDAP 단순 바인드로 비밀번호를 확인합니다. 틀리거나 서버에 접속하지 못하면 `UnauthorizedError` 입니다."""
    import ldap3  # 임포트가 느리고, `[coordinator] ldap_url` 을 적었을 때만 씁니다.

    name = account.split("\\", 1)[-1]
    user = f"{name}@{upn_suffix}" if upn_suffix else account
    server = ldap3.Server(ldap_url, connect_timeout=5)
    connection = ldap3.Connection(server, user=user, password=password, authentication=ldap3.SIMPLE)
    try:
        accepted = connection.bind()
    except ldap3.core.exceptions.LDAPException as error:
        raise UnauthorizedError(f"Cannot connect to the LDAP server: {ldap_url} ({error})") from None
    finally:
        connection.unbind()
    if not accepted:
        raise UnauthorizedError(f"The password of {account} is wrong.")
