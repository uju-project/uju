"""Calendar functions for model definitions.

A month is the integer YYYYMM and a date is the integer YYYYMMDD, both in the Gregorian calendar. The functions are
compiled together with the model when a definition calls them. Outside a model they are ordinary Python functions.
"""

from __future__ import annotations


def add_months(month: int, count: int) -> int:
    """The month `count` months after `month`. `count` may be negative."""
    months = month // 100 * 12 + month % 100 - 1 + count
    return months // 12 * 100 + months % 12 + 1


def months_between(first: int, last: int) -> int:
    """The number of months from the month `first` to the month `last`."""
    return (last // 100 - first // 100) * 12 + last % 100 - first % 100


def days_in_month(month: int) -> int:
    """The number of days in `month`."""
    return day_number(add_months(month, 1) * 100 + 1) - day_number(month * 100 + 1)


def day_number(date: int) -> int:
    """The number of days from 1970-01-01 to `date`. The difference of two day numbers is a number of days."""
    # 3월을 한 해의 첫 달로 세면 2월 29일이 해의 마지막 날입니다. 146097 은 400년의 날수입니다.
    months = date // 100 % 100 - 3
    year = date // 10000 + months // 12
    day_of_year = (153 * (months % 12) + 2) // 5 + date % 100 - 1
    return year * 365 + year // 4 - year // 100 + year // 400 + day_of_year - 719468


def date_of_day(day: int) -> int:
    """The date whose `day_number` is `day`."""
    day += 719468
    era = day // 146097
    day_of_era = day % 146097
    year = (day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146096) // 365
    day_of_year = day_of_era - (365 * year + year // 4 - year // 100)
    months = (5 * day_of_year + 2) // 153
    day_of_month = day_of_year - (153 * months + 2) // 5 + 1
    months += 2
    return (era * 400 + year + months // 12) * 10000 + (months % 12 + 1) * 100 + day_of_month


def add_days(date: int, count: int) -> int:
    """The date `count` days after `date`. `count` may be negative."""
    return date_of_day(day_number(date) + count)


def days_between(first: int, last: int) -> int:
    """The number of days from the date `first` to the date `last`."""
    return day_number(last) - day_number(first)


def full_years_between(first: int, last: int) -> int:
    """The number of full years from the date `first` to the date `last`, such as an age at the last birthday."""
    return (last - first) // 10000
