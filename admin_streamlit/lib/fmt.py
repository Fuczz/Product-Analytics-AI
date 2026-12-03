"""Vietnamese number formatting shared by pages."""


def number(value: float | int | None) -> str:
    return f"{value or 0:,.0f}".replace(",", ".")


def money(value: float | int | None) -> str:
    return f"{number(value)} ₫"
