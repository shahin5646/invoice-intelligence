from app.rules.gstin import check_digit, gstin_valid


def test_known_valid_and_changed_check_digit():
    assert gstin_valid("27AAPFU0939F1ZV")
    assert not gstin_valid("27AAPFU0939F1ZW")


def test_wrong_shape():
    assert not gstin_valid("27AAPFU0939F1XV")
    assert not gstin_valid("")


def test_generated_numbers_validate():
    body = "29ABCDE1234F1Z"
    assert gstin_valid(body + check_digit(body))
