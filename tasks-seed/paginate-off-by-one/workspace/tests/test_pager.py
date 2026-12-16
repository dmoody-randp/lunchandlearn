import pytest
from pager import page_info, paginate, total_pages

ITEMS = list(range(1, 11))  # 1..10


def test_first_page_starts_at_first_item():
    assert paginate(ITEMS, 1, 3) == [1, 2, 3]


def test_middle_page():
    assert paginate(ITEMS, 2, 3) == [4, 5, 6]


def test_last_partial_page():
    assert paginate(ITEMS, 4, 3) == [10]


def test_page_past_end_is_empty():
    assert paginate(ITEMS, 5, 3) == []


def test_exact_multiple_has_no_extra_page():
    assert total_pages(9, 3) == 3
    assert paginate(list(range(9)), 3, 3) == [6, 7, 8]


def test_total_pages_rounds_up():
    assert total_pages(10, 3) == 4
    assert total_pages(1, 50) == 1


def test_total_pages_empty():
    assert total_pages(0, 10) == 0


def test_invalid_arguments():
    with pytest.raises(ValueError):
        paginate(ITEMS, 0, 3)
    with pytest.raises(ValueError):
        paginate(ITEMS, 1, 0)
    with pytest.raises(ValueError):
        total_pages(5, 0)


def test_page_info_flags():
    first = page_info(ITEMS, 1, 4)
    assert first["items"] == [1, 2, 3, 4]
    assert first["total_pages"] == 3
    assert first["has_prev"] is False and first["has_next"] is True
    last = page_info(ITEMS, 3, 4)
    assert last["items"] == [9, 10]
    assert last["has_next"] is False and last["has_prev"] is True
