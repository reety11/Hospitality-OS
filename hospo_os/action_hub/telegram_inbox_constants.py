from __future__ import annotations

INBOX_OPEN_ACTION = "inbox_open"
INBOX_LIST_ACTION = "inbox_list"
INBOX_ITEM_ACTION = "inbox_item"
INBOX_BACK_ACTION = "inbox_back"

INBOX_TAB_REVIEW = "review"
INBOX_TAB_ALERTS = "alerts"

INBOX_FILTER_ALL = "all"
INBOX_FILTER_TRIAGE = "triage"
INBOX_FILTER_DRAFTS = "drafts"
INBOX_FILTER_REASSIGN = "reassign"

INBOX_KIND_DRAFT = "draft"
INBOX_KIND_TRIAGE = "triage"
INBOX_KIND_REASSIGN = "reassign"
INBOX_KIND_ALERT = "alert"


def build_inbox_open_callback(
    tab: str = INBOX_TAB_REVIEW,
    filter_key: str = INBOX_FILTER_ALL,
) -> str:
    return f"{INBOX_OPEN_ACTION}:{tab}:{filter_key}"


def build_inbox_list_callback(
    tab: str,
    page: int,
    filter_key: str = INBOX_FILTER_ALL,
) -> str:
    return f"{INBOX_LIST_ACTION}:{tab}:{page}:{filter_key}"


def build_inbox_item_callback(
    tab: str,
    kind: str,
    item_id: str,
    page: int,
    filter_key: str = INBOX_FILTER_ALL,
) -> str:
    return f"{INBOX_ITEM_ACTION}:{tab}:{kind}:{item_id}:{page}:{filter_key}"


def build_inbox_back_callback(
    tab: str,
    item_id: str,
    page: int,
    filter_key: str = INBOX_FILTER_ALL,
) -> str:
    return f"{INBOX_BACK_ACTION}:{tab}:{item_id}:{page}:{filter_key}"
