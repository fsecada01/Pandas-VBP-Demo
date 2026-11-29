"""Chart honesty rules: gaps stay gaps and lines never cross a break."""

import numpy as np
import pandas as pd

from metrics import charts


def _annual(years, values):
    return pd.DataFrame(
        {
            "period": pd.to_datetime([f"{y}-01-01" for y in years]),
            "value": values,
        }
    )


def _line_traces(fig):
    return [t for t in fig.data if t.mode and "lines" in t.mode and t.name]


def test_missing_year_is_nan_not_zero_and_not_interpolated():
    fig = charts.new_figure()
    charts.add_series(
        fig, _annual([2018, 2019, 2021], [1.0, 2.0, 4.0]), "s", color="#000"
    )
    trace = fig.data[0]
    ys = list(trace.y)
    assert len(ys) == 4  # 2018..2021 complete range
    assert np.isnan(ys[2])  # 2020 is a gap
    assert 0 not in ys
    assert trace.connectgaps is False


def test_break_splits_the_line_and_draws_a_marker():
    fig = charts.new_figure()
    df = _annual(range(2014, 2021), [1, 2, 3, 4, 5, 6, 7])
    charts.add_series(fig, df, "s", color="#000", breaks=(charts.S10_BREAK,))
    traces = _line_traces(fig)
    assert len(traces) == 2
    first, second = traces
    assert max(first.x) < "2017-01-01" <= min(second.x)
    assert [s.x0 for s in fig.layout.shapes] == ["2017-01-01"]
    assert sum(t.showlegend is not False for t in traces) == 1  # one legend row


def test_band_adds_fill_between_low_and_high():
    fig = charts.new_figure()
    df = _annual([2014, 2015], [2.0, 3.0]).assign(
        low=[1.0, 2.0], high=[3.0, 4.0]
    )
    charts.add_series(fig, df, "est", color="#D55E00", band=True)
    fills = [t for t in fig.data if t.fill == "tonexty"]
    assert len(fills) == 1
    assert list(fills[0].y) == [1.0, 2.0]


def test_to_spec_is_json_serialisable_with_nan():
    fig = charts.new_figure()
    charts.add_series(fig, _annual([2018, 2020], [1.0, 2.0]), "s", color="#000")
    spec = charts.to_spec(fig)
    assert spec["data"][0]["y"] == [1.0, None, 2.0]  # NaN becomes null, never 0
