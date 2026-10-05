"""Each lead's own time zone, so a window opens in the lead's local hours.

Order: CSV `timezone` column -> `state` / `province` column -> phone prefix
(US/CA area code, AU landline) -> '' = the country's main zone (Settings).
A state that spans two zones uses the zone most of its people live in.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

NY, CHI, DEN, PHX, LA = "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles"

# state code -> (name, zone, area codes)
US_STATES = {
    "AL": ("alabama", CHI, "205 251 256 334 659 938"),
    "AK": ("alaska", "America/Anchorage", "907"),
    "AZ": ("arizona", PHX, "480 520 602 623 928"),
    "AR": ("arkansas", CHI, "327 479 501 870"),
    "CA": ("california", LA, "209 213 279 310 323 341 350 369 408 415 424 442 510 530 559 562 619 626 628 "
                             "650 657 661 669 707 714 747 760 805 818 820 831 837 840 858 909 916 925 949 951"),
    "CO": ("colorado", DEN, "303 719 720 748 970 983"),
    "CT": ("connecticut", NY, "203 475 860 959"),
    "DE": ("delaware", NY, "302"),
    "DC": ("district of columbia", NY, "202 771"),
    "FL": ("florida", NY, "239 305 321 324 352 386 407 448 561 645 656 689 727 728 754 772 786 813 850 863 "
                          "904 941 954"),
    "GA": ("georgia", NY, "229 404 470 478 678 706 762 770 912 943"),
    "HI": ("hawaii", "Pacific/Honolulu", "808"),
    "ID": ("idaho", "America/Boise", "208 986"),
    "IL": ("illinois", CHI, "217 224 309 312 331 447 464 618 630 708 730 773 779 815 847 861 872"),
    "IN": ("indiana", NY, "260 317 463 574 765 812 930"),
    "IA": ("iowa", CHI, "319 515 563 641 712"),
    "KS": ("kansas", CHI, "316 620 785 913"),
    "KY": ("kentucky", NY, "502 606 859"),
    "LA": ("louisiana", CHI, "225 318 337 504 985"),
    "ME": ("maine", NY, "207"),
    "MD": ("maryland", NY, "227 240 301 410 443 667"),
    "MA": ("massachusetts", NY, "339 351 413 508 617 774 781 857 978"),
    "MI": ("michigan", NY, "231 248 269 313 517 586 616 679 734 810 906 947 989"),
    "MN": ("minnesota", CHI, "218 320 507 612 651 763 924 952"),
    "MS": ("mississippi", CHI, "228 471 601 662 769"),
    "MO": ("missouri", CHI, "235 314 417 557 573 636 660 816 975"),
    "MT": ("montana", DEN, "406"),
    "NE": ("nebraska", CHI, "308 402 531"),
    "NV": ("nevada", LA, "702 725 775"),
    "NH": ("new hampshire", NY, "603"),
    "NJ": ("new jersey", NY, "201 551 609 640 732 848 856 862 908 973"),
    "NM": ("new mexico", DEN, "505 575"),
    "NY": ("new york", NY, "212 315 329 332 347 363 516 518 585 607 624 631 646 680 716 718 838 845 914 917 "
                           "929 934"),
    "NC": ("north carolina", NY, "252 336 472 704 743 828 910 919 980 984"),
    "ND": ("north dakota", CHI, "701"),
    "OH": ("ohio", NY, "216 220 234 283 326 330 380 419 436 440 513 567 614 740 937"),
    "OK": ("oklahoma", CHI, "405 539 572 580 918"),
    "OR": ("oregon", LA, "458 503 541 971"),
    "PA": ("pennsylvania", NY, "215 223 267 272 412 445 484 570 582 610 717 724 814 835 878"),
    "RI": ("rhode island", NY, "401"),
    "SC": ("south carolina", NY, "803 821 839 843 854 864"),
    "SD": ("south dakota", CHI, "605"),
    "TN": ("tennessee", CHI, "615 629 731 901 931"),
    "TX": ("texas", CHI, "210 214 254 281 325 346 361 409 430 432 469 512 682 713 726 737 806 817 830 832 "
                         "903 936 940 945 956 972 979"),
    "UT": ("utah", DEN, "385 435 801"),
    "VT": ("vermont", NY, "802"),
    "VA": ("virginia", NY, "276 434 540 571 686 703 757 804 826 948"),
    "WA": ("washington", LA, "206 253 360 425 509 564"),
    "WV": ("west virginia", NY, "304 681"),
    "WI": ("wisconsin", CHI, "262 274 353 414 534 608 715 920"),
    "WY": ("wyoming", DEN, "307"),
}
# Area codes whose zone differs from their state's main zone.
US_AREA_OVERRIDES = {
    "219": CHI,  # NW Indiana
    "270": CHI, "364": CHI,  # western Kentucky
    "423": NY, "865": NY,  # east Tennessee
    "915": DEN,  # El Paso
}

CA_PROVINCES = {
    "BC": ("british columbia", "America/Vancouver", "236 250 257 604 672 778"),
    "AB": ("alberta", "America/Edmonton", "368 403 587 780 825"),
    "SK": ("saskatchewan", "America/Regina", "306 474 639"),
    "MB": ("manitoba", "America/Winnipeg", "204 431 584"),
    "ON": ("ontario", "America/Toronto", "226 249 289 343 365 382 387 416 437 519 548 613 647 683 705 742 "
                                         "753 807 905 942"),
    "QC": ("quebec", "America/Toronto", "263 354 367 418 438 450 460 468 514 579 581 819 873"),
    "NB": ("new brunswick", "America/Halifax", "428 506"),
    "NS": ("nova scotia", "America/Halifax", "782 902"),
    "PE": ("prince edward island", "America/Halifax", ""),
    "NL": ("newfoundland and labrador", "America/St_Johns", "709 879"),
    "YT": ("yukon", "America/Whitehorse", ""),
    "NT": ("northwest territories", "America/Edmonton", "867"),
    "NU": ("nunavut", "America/Iqaluit", ""),
}

AU_STATES = {
    "NSW": ("new south wales", "Australia/Sydney"),
    "ACT": ("australian capital territory", "Australia/Sydney"),
    "VIC": ("victoria", "Australia/Melbourne"),
    "TAS": ("tasmania", "Australia/Hobart"),
    "QLD": ("queensland", "Australia/Brisbane"),
    "SA": ("south australia", "Australia/Adelaide"),
    "NT": ("northern territory", "Australia/Darwin"),
    "WA": ("western australia", "Australia/Perth"),
}
# AU landlines: 02 NSW/ACT, 03 VIC/TAS, 07 QLD. 08 covers SA/WA/NT (three zones)
# and 04 mobiles carry no place, so those use the state column or the main zone.
AU_PREFIX = {"2": "Australia/Sydney", "3": "Australia/Melbourne", "7": "Australia/Brisbane"}


def _index(table: dict) -> tuple[dict, dict]:
    by_name, by_area = {}, {}
    for code, row in table.items():
        by_name[code.lower()] = row[1]
        by_name[row[0]] = row[1]
        for area in (row[2].split() if len(row) > 2 else []):
            by_area[area] = row[1]
    return by_name, by_area


_US_NAME, _US_AREA = _index(US_STATES)
_US_AREA.update(US_AREA_OVERRIDES)
_CA_NAME, _CA_AREA = _index(CA_PROVINCES)
_AU_NAME, _ = _index(AU_STATES)
STATE_ZONES = {"US": _US_NAME, "CA": _CA_NAME, "AU": _AU_NAME}


def valid_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
        return "/" in name or name == "UTC"
    except Exception:  # noqa: BLE001
        return False


def _value(row: dict, *names: str) -> str:
    lower = {(k or "").strip().lower(): (v or "").strip() for k, v in (row or {}).items()}
    for name in names:
        if lower.get(name):
            return lower[name]
    return ""


def lead_zone(country: str, phone: str, row: dict | None = None) -> str:
    """IANA zone for this lead, or '' when only the country's main zone is known."""
    tz = _value(row or {}, "timezone", "time_zone", "tz")
    if tz and valid_zone(tz):
        return tz
    state = _value(row or {}, "state", "province", "region").lower().replace(".", "").strip()
    names = STATE_ZONES.get(country, {})
    if state and state in names:
        return names[state]
    if country in ("US", "CA") and phone.startswith("+1") and len(phone) == 12:
        return (_US_AREA if country == "US" else _CA_AREA).get(phone[2:5], "")
    if country == "AU" and phone.startswith("+61") and len(phone) >= 4:
        return AU_PREFIX.get(phone[3], "")
    return ""
