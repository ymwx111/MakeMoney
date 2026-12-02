"""One isolated BaoStock session. The SDK uses a global, blocking socket."""
from contextlib import redirect_stdout
from datetime import date
import json
import sys

import baostock as bs


def read_history(code, start, end):
    if bs.login().error_code != "0":
        return []
    try:
        response = bs.query_history_k_data_plus(
            code, "date,open,high,low,close,volume,amount,pctChg,turn",
            start_date=date.fromisoformat(start).isoformat(), end_date=date.fromisoformat(end).isoformat(),
            frequency="d", adjustflag="2")
        rows = []
        while response.error_code == "0" and response.next():
            rows.append(response.get_row_data())
        return rows if response.error_code == "0" else []
    finally:
        bs.logout()


def read_profile(code):
    if bs.login().error_code != "0":
        return {}
    try:
        basic = bs.query_stock_basic(code)
        if basic.error_code != "0" or not basic.next():
            return {}
        row = dict(zip(basic.fields, basic.get_row_data()))
        if row.get("code") != code or row.get("type") != "1":
            return {}
        industry = bs.query_stock_industry(code)
        sector = {}
        if industry.error_code == "0" and industry.next():
            sector = dict(zip(industry.fields, industry.get_row_data()))
        return {"name": row["code_name"], "industry": sector.get("industry") or None,
                "listing_date": row.get("ipoDate") or None, "profile_source": "BaoStock"}
    finally:
        bs.logout()


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        result = read_profile(sys.argv[2]) if sys.argv[1] == "profile" else read_history(*sys.argv[1:])
    print(json.dumps(result))
