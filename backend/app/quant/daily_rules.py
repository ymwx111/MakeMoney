"""Validated, serializable daily research rules. All percentages name their unit."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Window = Annotated[int, Field(strict=True, ge=1, le=500)]
Rate = Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)]
ASHARE_CODE_PATTERN = r"^(?:60[0135]|68[89]|00[0123]|30[01]|[48]\d{2}|92\d)\d{3}$"
AShareCode = Annotated[str, Field(pattern=ASHARE_CODE_PATTERN,
                                  min_length=6, max_length=6)]


class RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Breakout(RuleModel):
    kind: Literal["breakout", "breakdown"]
    window: Window


class VolumeRatio(RuleModel):
    kind: Literal["volume_ratio"]
    window: Window
    multiplier: float = Field(gt=0, le=1000)


class MovingCross(RuleModel):
    kind: Literal["ma_cross_up", "ma_cross_down"]
    fast: Window
    slow: Window

    @model_validator(mode="after")
    def windows_ordered(self):
        if self.fast >= self.slow:
            raise ValueError("短均线窗口须小于长均线窗口")
        return self


class MovingLevel(RuleModel):
    kind: Literal["above_ma", "below_ma"]
    window: Window


class DailyChange(RuleModel):
    kind: Literal["return_above", "return_below"]
    window: Window
    threshold_pct: float = Field(ge=-100, le=10000)


class RollingOperand(RuleModel):
    field: Literal["open", "high", "low", "close", "volume"]
    aggregate: Literal["value", "mean", "max", "min"] = "value"
    window: Window = 1
    lag: int = Field(default=0, strict=True, ge=0, le=500)
    multiplier: float = Field(default=1, gt=0, le=10000)

    @model_validator(mode="after")
    def scalar_window(self):
        if self.aggregate == "value" and self.window != 1:
            raise ValueError("单值条件的窗口必须为 1")
        return self


class ConstantOperand(RuleModel):
    value: float = Field(ge=-1e15, le=1e15)


class Comparison(RuleModel):
    kind: Literal["compare"]
    left: RollingOperand | ConstantOperand
    op: Literal["gt", "gte", "lt", "lte", "cross_up", "cross_down"]
    right: RollingOperand | ConstantOperand

    @model_validator(mode="after")
    def compatible_units(self):
        if isinstance(self.left, RollingOperand) and isinstance(self.right, RollingOperand):
            if (self.left.field == "volume") != (self.right.field == "volume"):
                raise ValueError("成交量和价格的单位不同，无法直接比较")
        return self


Condition = Annotated[Breakout | VolumeRatio | MovingCross | MovingLevel | DailyChange | Comparison,
                      Field(discriminator="kind")]


def lookback(rule):
    if isinstance(rule, Comparison):
        windows = [o.lag + o.window - 1 for o in (rule.left, rule.right) if isinstance(o, RollingOperand)]
        return max(windows, default=0) + int(rule.op.startswith("cross"))
    if isinstance(rule, MovingCross):
        return rule.slow
    return rule.window - int(isinstance(rule, MovingLevel))


class DailySpec(RuleModel):
    mode: Literal["chart", "event", "strategy"]
    symbol: AShareCode
    start_date: date | None = None
    end_date: date | None = None
    recent_bars: int | None = Field(default=None, strict=True, ge=1, le=10000)
    ma_windows: list[Window] = Field(default_factory=list, max_length=8)
    conditions: list[Condition] = Field(default_factory=list, max_length=8)
    combine: Literal["all", "any"] = "all"
    exit_conditions: list[Condition] = Field(default_factory=list, max_length=8)
    exit_combine: Literal["all", "any"] = "all"
    hold_days: int | None = Field(default=5, strict=True, ge=1, le=500)
    exit_at: Literal["close", "open"] = "close"
    position_pct: float = Field(default=100, gt=0, le=100)
    initial_capital: float = Field(default=100000, ge=1, le=1e12)
    commission_rate: Rate = 0.00025
    min_commission: float = Field(default=5, ge=0, le=10000)
    stamp_duty_rate: Rate = 0.0005
    slippage_pct: Rate = 0.001

    @model_validator(mode="after")
    def coherent(self):
        if self.start_date and self.recent_bars:
            raise ValueError("指定起始日期与最近 N 根是两种不同区间，请选择一个")
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("开始日期须早于或等于结束日期")
        if any(d and d.year < 1990 for d in (self.start_date, self.end_date)):
            raise ValueError("日期须在 1990 年及以后")
        if self.mode in {"event", "strategy"} and not self.conditions:
            raise ValueError("需要至少一个可执行的入场条件")
        if self.mode == "strategy" and self.hold_days is None and not self.exit_conditions:
            raise ValueError("策略需要明确持有期或退出条件")
        if self.mode == "event" and self.hold_days is None:
            raise ValueError("事件研究需要观察期")
        if self.start_date is None and self.recent_bars is None:
            self.recent_bars = 120
        return self

    @property
    def warmup(self):
        # One pre-range close is also useful for pct change and price limit checks.
        lengths = [1, *(window - 1 for window in self.ma_windows)]
        lengths.extend(lookback(rule) for rule in self.conditions + self.exit_conditions)
        return max(lengths)
