# SPDX-License-Identifier: GPL-3.0-or-later
"""Mastery: keeps web pages off the local link. Any site open in a browser can call localhost; only Studio should."""

LOCAL = ("localhost", "127.0.0.1")


def from_web_page(headers) -> bool:
    """True if a browser sent this (headers: anything with a get that takes lower-case names).

    Browsers add Origin or Sec-Fetch-Site and a page can't take them off; Studio sends neither (checked 2026-12-16,
    RequestAsync and CreateWebStreamClient). The Host check stops a site whose name was pointed at this PC.
    """
    if headers.get("origin") is not None or headers.get("sec-fetch-site") is not None:
        return True
    host = headers.get("host")
    return host is not None and host.strip().lower().rsplit(":", 1)[0] not in LOCAL
