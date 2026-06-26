from btreedb import format as fmt


def test_int_roundtrip():
    assert fmt.read_u16(fmt.u16(40000), 0) == 40000
    assert fmt.read_u32(fmt.u32(4_000_000_000), 0) == 4_000_000_000
    assert fmt.read_u8(fmt.u8(200), 0) == 200


def test_constants_sane():
    assert fmt.MAGIC == b"BTRDB1"
    assert len(fmt.MAGIC) == 6
    assert fmt.PAGE_HEADER_SIZE == 8
    assert fmt.INTERNAL_SLOTS_OFF == fmt.PAGE_HEADER_SIZE + 4
    assert fmt.NO_PAGE == 0xFFFFFFFF
    assert fmt.MIN_PAGE_SIZE <= fmt.DEFAULT_PAGE_SIZE <= fmt.MAX_PAGE_SIZE
