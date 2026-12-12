ALLOWED_DOMAINS = {"acme.co.kr", "acme-shop.co.kr"}


def is_company_email(addr: str) -> bool:
    return addr.split("@", 1)[1].lower() in ALLOWED_DOMAINS
