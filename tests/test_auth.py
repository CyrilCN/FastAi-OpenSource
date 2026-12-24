from app.auth import hash_password, verify_password


def test_password_roundtrip():
    stored = hash_password("correct horse battery staple", iterations=10_000)
    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("correct horse battery staple", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("", stored)
    assert not verify_password("anything", None)


def test_password_salt_is_random():
    one = hash_password("same", iterations=1_000)
    two = hash_password("same", iterations=1_000)
    assert one != two
    assert verify_password("same", one)
    assert verify_password("same", two)
