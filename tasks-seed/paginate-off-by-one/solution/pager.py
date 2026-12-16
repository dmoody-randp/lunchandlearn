"""Tiny pagination helpers used by the listing endpoints."""


def total_pages(total_items: int, page_size: int) -> int:
    """Number of pages needed to show ``total_items`` items."""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    return -(-total_items // page_size)


def paginate(items, page: int, page_size: int):
    """Return the items on 1-based ``page``.

    Pages beyond the last page return an empty list. ``page`` < 1 or
    ``page_size`` < 1 raise ``ValueError``.
    """
    if page < 1:
        raise ValueError("page must be >= 1")
    if page_size < 1:
        raise ValueError("page_size must be >= 1")
    start = (page - 1) * page_size
    end = start + page_size
    return list(items[start:end])


def page_info(items, page: int, page_size: int) -> dict:
    """Metadata for a page: its items, page count and next/previous flags."""
    pages = total_pages(len(items), page_size)
    return {
        "items": paginate(items, page, page_size),
        "page": page,
        "total_pages": pages,
        "has_next": page < pages,
        "has_prev": page > 1,
    }
