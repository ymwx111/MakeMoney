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


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        result = read_history(*sys.argv[1:])
    print(json.dumps(result))
