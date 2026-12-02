"""Order official catalog entries by their shop IDs (newest assigned first)."""

NEW_ARRIVAL_COUNT = 80


def _rank(item):
    try:
        number = int(item.get("id") or 0)
    except (TypeError, ValueError):
        return 0
    # Six and seven digit IDs are special/test variants, not release sequence IDs.
    return number if 0 < number < 100000 else 0


def ordered_catalog(catalog):
    catalog = dict(catalog or {})
    for key in ("weapons", "skins"):
        catalog[key] = sorted(catalog.get(key) or [],
                              key=lambda item: (-_rank(item), str(item.get("code") or "")))
    return catalog


def new_arrival_codes(catalog):
    weapons = ordered_catalog(catalog)["weapons"]
    return {item["code"] for item in weapons[:NEW_ARRIVAL_COUNT]
            if _rank(item) and item.get("code")}
