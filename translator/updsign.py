"""Цифровая подпись обновлений (Ed25519, RFC 8032).

Список файлов новой версии (modules.json) подписывается закрытым ключом, который лежит только
на компьютере автора и на сервер не попадает. Программа проверяет подпись открытым ключом,
зашитым ниже. Даже если сервер взломают и подменят файлы, подделать подпись без закрытого ключа
нельзя — и программа такое «обновление» не поставит.

Реализация — эталонная из RFC 8032 на чистом Python (без сторонних библиотек): одна проверка
занимает десятки миллисекунд, а нужна раз в несколько часов.
"""

import hashlib

# Открытый ключ проверки обновлений. Закрытая пара — в %USERPROFILE%\\.forever-translator\\update-signing.key
PUBLIC_KEY_HEX = "53d9506a0c55a742cd950c731861aa1ea5f95fc74913485cb69a582a00e313c5"

_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


_D = -121665 * _inv(121666) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _sha512_int(data: bytes) -> int:
    return int.from_bytes(hashlib.sha512(data).digest(), "little")


def _add(p1: tuple, p2: tuple) -> tuple:
    a = (p1[1] - p1[0]) * (p2[1] - p2[0]) % _P
    b = (p1[1] + p1[0]) * (p2[1] + p2[0]) % _P
    c = 2 * p1[3] * p2[3] * _D % _P
    d = 2 * p1[2] * p2[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(scalar: int, point: tuple) -> tuple:
    result = (0, 1, 1, 0)
    while scalar > 0:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _equal(p1: tuple, p2: tuple) -> bool:
    return (p1[0] * p2[2] - p2[0] * p1[2]) % _P == 0 and (p1[1] * p2[2] - p2[1] * p1[2]) % _P == 0


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(point: tuple) -> bytes:
    zinv = _inv(point[2])
    x, y = point[0] * zinv % _P, point[1] * zinv % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(data: bytes) -> tuple | None:
    if len(data) != 32:
        return None
    y = int.from_bytes(data, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _expand(secret: bytes) -> tuple[int, bytes]:
    if len(secret) != 32:
        raise ValueError("закрытый ключ — 32 байта")
    digest = hashlib.sha512(secret).digest()
    a = int.from_bytes(digest[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, digest[32:]


def public_key(secret: bytes) -> bytes:
    return _compress(_mul(_expand(secret)[0], _G))


def sign(secret: bytes, message: bytes) -> bytes:
    a, prefix = _expand(secret)
    pub = _compress(_mul(a, _G))
    r = _sha512_int(prefix + message) % _Q
    r_enc = _compress(_mul(r, _G))
    h = _sha512_int(r_enc + pub + message) % _Q
    return r_enc + int.to_bytes((r + h * a) % _Q, 32, "little")


def verify(pub: bytes, message: bytes, signature: bytes) -> bool:
    if len(pub) != 32 or len(signature) != 64:
        return False
    a_point = _decompress(pub)
    r_point = _decompress(signature[:32])
    if a_point is None or r_point is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _Q:
        return False
    h = _sha512_int(signature[:32] + pub + message) % _Q
    return _equal(_mul(s, _G), _add(r_point, _mul(h, a_point)))


def verify_update(message: bytes, signature_text: str) -> bool:
    """Подпись modules.json (hex) против зашитого открытого ключа."""
    try:
        signature = bytes.fromhex(signature_text.strip())
        return verify(bytes.fromhex(PUBLIC_KEY_HEX), message, signature)
    except ValueError:
        return False
